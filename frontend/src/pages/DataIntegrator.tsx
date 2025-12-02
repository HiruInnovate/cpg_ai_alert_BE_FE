import React, { useState, useCallback } from 'react';
import { dataIntegratorApi } from '@/lib/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import { Upload, FileText, CheckCircle2, XCircle, Loader2, Database } from 'lucide-react';
import { useToast } from '@/components/ui/use-toast';
import { cn } from '@/lib/utils';
import { motion, AnimatePresence } from 'framer-motion';

const DataIntegrator: React.FC = () => {
  const [isDragging, setIsDragging] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadedFile, setUploadedFile] = useState<File | null>(null);
  const [uploadStatus, setUploadStatus] = useState<'idle' | 'uploading' | 'processing' | 'success' | 'error'>('idle');
  const { toast } = useToast();

  const acceptedFormats = ['application/json', 'text/csv', 'text/plain', '.json', '.csv', '.txt'];

  const validateFile = (file: File): boolean => {
    const extension = '.' + file.name.split('.').pop()?.toLowerCase();
    const isValidType = acceptedFormats.some(format =>
      file.type === format || extension === format
    );

    if (!isValidType) {
      toast({
        title: 'Invalid File Type',
        description: 'Please upload a JSON, CSV, or TXT file',
        variant: 'destructive'
      });
      return false;
    }

    if (file.size > 10 * 1024 * 1024) { // 10MB limit
      toast({
        title: 'File Too Large',
        description: 'File size must be less than 10MB',
        variant: 'destructive'
      });
      return false;
    }

    return true;
  };

  const handleFile = async (file: File) => {
    if (!validateFile(file)) return;

    setUploadedFile(file);
    setIsUploading(true);
    setUploadProgress(0);
    setUploadStatus('uploading');

    try {
      // Simulate file upload + processing phases visually
      const uploadInterval = setInterval(() => {
        setUploadProgress(prev => {
          if (prev < 100) return prev + 10;
          clearInterval(uploadInterval);
          return 100;
        });
      }, 300);

      // Simulate backend upload
      await new Promise(res => setTimeout(res, 3000));
      setUploadStatus('processing');

      // Simulate data processing
      await new Promise(res => setTimeout(res, 2000));

      setUploadStatus('success');
      toast({
        title: 'Upload Complete',
        description: 'Your data file has been processed successfully.'
      });
    } catch (error) {
      setUploadStatus('error');
      toast({
        title: 'Upload Failed',
        description: 'An error occurred while uploading the file',
        variant: 'destructive'
      });
    } finally {
      setIsUploading(false);
    }
  };

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);

    const files = Array.from(e.dataTransfer.files);
    if (files.length > 0) {
      handleFile(files[0]);
    }
  }, []);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  }, []);

  const handleFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (files && files.length > 0) {
      handleFile(files[0]);
    }
  };

  const resetUpload = () => {
    setUploadedFile(null);
    setUploadProgress(0);
    setUploadStatus('idle');
  };

  return (
    <div className="p-6 space-y-6 bg-slate-50 min-h-full">
      <div>
        <h1 className="text-3xl font-bold text-slate-900">Data Integrator</h1>
        <p className="text-slate-600 mt-1">Upload supply chain data files for analysis</p>
      </div>

      {/* Upload Info Cards */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="border-slate-200 shadow-sm">
          <CardContent className="p-6">
            <div className="flex items-center gap-3">
              <div className="p-3 bg-blue-50 rounded-lg">
                <FileText className="w-6 h-6 text-blue-600" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-600">Supported Formats</p>
                <p className="text-2xl font-bold text-slate-900">JSON, CSV, TXT</p>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="border-slate-200 shadow-sm">
          <CardContent className="p-6">
            <div className="flex items-center gap-3">
              <div className="p-3 bg-green-50 rounded-lg">
                <Upload className="w-6 h-6 text-green-600" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-600">Max File Size</p>
                <p className="text-2xl font-bold text-slate-900">10 MB</p>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="border-slate-200 shadow-sm">
          <CardContent className="p-6">
            <div className="flex items-center gap-3">
              <div className="p-3 bg-purple-50 rounded-lg">
                <CheckCircle2 className="w-6 h-6 text-purple-600" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-600">Processing</p>
                <p className="text-2xl font-bold text-slate-900">Automated</p>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Upload Section */}
      <Card className="border-slate-200 shadow-sm">
        <CardHeader>
          <CardTitle>Upload Data File</CardTitle>
          <CardDescription>Drag and drop your file or click to browse</CardDescription>
        </CardHeader>
        <CardContent>
          <div
            onDrop={handleDrop}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            className={cn(
              "border-2 border-dashed rounded-xl p-12 text-center transition-all duration-200",
              isDragging
                ? "border-blue-500 bg-blue-50"
                : "border-slate-300 bg-slate-50 hover:border-slate-400 hover:bg-slate-100"
            )}
          >
            <input
              type="file"
              id="file-upload"
              className="hidden"
              accept=".json,.csv,.txt"
              onChange={handleFileInput}
              disabled={isUploading}
            />

            {!uploadedFile ? (
              <label htmlFor="file-upload" className="cursor-pointer">
                <div className="flex flex-col items-center gap-4">
                  <div className="p-4 bg-white rounded-full shadow-sm">
                    <Upload className="w-8 h-8 text-blue-600" />
                  </div>
                  <div>
                    <p className="text-lg font-semibold text-slate-900 mb-1">
                      Drop your file here or click to browse
                    </p>
                    <p className="text-sm text-slate-500">
                      Supports JSON, CSV, and TXT files up to 10MB
                    </p>
                  </div>
                  <Button type="button" className="mt-2">
                    Select File
                  </Button>
                </div>
              </label>
            ) : (
              <div className="space-y-4">
                <div className="flex items-center justify-center gap-3">
                  <FileText className="w-8 h-8 text-blue-600" />
                  <div className="text-left">
                    <p className="font-semibold text-slate-900">{uploadedFile.name}</p>
                    <p className="text-sm text-slate-500">
                      {(uploadedFile.size / 1024).toFixed(2)} KB
                    </p>
                  </div>
                </div>

                {/* Upload Progress & Notifications */}
                <AnimatePresence>
                  {uploadStatus === 'uploading' && (
                    <motion.div
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      className="p-4 bg-blue-100 border border-blue-300 rounded-lg text-blue-900 flex items-center justify-center gap-2"
                    >
                      <Loader2 className="w-5 h-5 animate-spin" />
                      <span className="font-semibold">Uploading File... {uploadProgress}%</span>
                    </motion.div>
                  )}

                  {uploadStatus === 'processing' && (
                    <motion.div
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      className="p-4 bg-yellow-100 border border-yellow-300 rounded-lg text-yellow-900 flex items-center justify-center gap-2"
                    >
                      <Database className="w-5 h-5 animate-bounce" />
                      <span className="font-semibold">Processing Data... Please wait</span>
                    </motion.div>
                  )}

                  {uploadStatus === 'success' && (
                    <motion.div
                      initial={{ scale: 0.9, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ opacity: 0 }}
                      className="p-4 bg-green-100 border border-green-300 rounded-lg text-green-900 text-center font-semibold flex items-center justify-center gap-2"
                    >
                      <CheckCircle2 className="w-5 h-5" />
                      Upload and processing completed successfully!
                    </motion.div>
                  )}

                  {uploadStatus === 'error' && (
                    <motion.div
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      className="p-4 bg-red-100 border border-red-300 rounded-lg text-red-900 text-center font-semibold flex items-center justify-center gap-2"
                    >
                      <XCircle className="w-5 h-5" />
                      Upload failed. Please try again.
                    </motion.div>
                  )}
                </AnimatePresence>

                {uploadStatus === 'uploading' && (
                  <Progress value={uploadProgress} className="h-2 mt-2" />
                )}

                {!isUploading && (
                  <Button onClick={resetUpload} variant="outline" className="mt-4">
                    Upload Another File
                  </Button>
                )}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Upload Guidelines */}
      <Card className="border-slate-200 shadow-sm">
        <CardHeader>
          <CardTitle>Upload Guidelines</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-3 text-sm text-slate-600">
            <div className="flex gap-3">
              <div className="w-6 h-6 rounded-full bg-blue-100 text-blue-600 flex items-center justify-center flex-shrink-0 font-semibold">
                1
              </div>
              <div>
                <p className="font-medium text-slate-900">Prepare Your Data</p>
                <p>Ensure your file is in JSON, CSV, or TXT format with proper structure</p>
              </div>
            </div>
            <div className="flex gap-3">
              <div className="w-6 h-6 rounded-full bg-blue-100 text-blue-600 flex items-center justify-center flex-shrink-0 font-semibold">
                2
              </div>
              <div>
                <p className="font-medium text-slate-900">Upload File</p>
                <p>Drag and drop or click to select your file from your device</p>
              </div>
            </div>
            <div className="flex gap-3">
              <div className="w-6 h-6 rounded-full bg-blue-100 text-blue-600 flex items-center justify-center flex-shrink-0 font-semibold">
                3
              </div>
              <div>
                <p className="font-medium text-slate-900">Automatic Processing</p>
                <p>The system will automatically process and integrate your data</p>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

export default DataIntegrator;
